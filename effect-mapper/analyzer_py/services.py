"""Libraries that reach outside: MCP, HTTP, programs, databases, clouds, browsers, documents."""

import re

import aws_table
import tables as T
import targets
from values import (
    DATA,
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
    const,
    derive,
    flat,
    gap,
    is_str,
    mk,
    pieces,
    some,
    strings,
    taint,
    union,
)

VERBS = {"get", "head", "options", "post", "put", "patch", "delete"}
READS = {"get", "head", "options"}
OBJECTS = {  # libraries whose results are objects with calls of their own
    "github",
    "github3",
    "gitlab",
    "jira",
    "praw",
    "asyncpraw",
    "docker",
    "podman",
    "aiodocker",
    "gspread",
    "azure",
    "azure.storage",
    "azure.keyvault",
    "azure.mgmt",
    "azure.devops",
    "discord",
    "pyairtable",
    "boxsdk",
    "O365",
    "yfinance",
    "telethon",
    "msrest",
    "databricks",
    "e2b",
    "e2b_code_interpreter",
    "kubernetes",
    "kubernetes_asyncio",
    "elasticsearch",
    "opensearchpy",
    "wikipedia",
    "wikipediaapi",
    "pytube",
    "youtube_transcript_api",
}
PLAIN = T.STR | set(
    T.W(
        "items keys values append extend pop json dict model_dump model_dump_json to_dict to_json"
        " model_validate model_construct parse_obj mount update_headers close aclose with_options"
        " with_raw_response with_streaming_response configure as_dict"
        " set_api_key set_token isoformat strftime total_seconds __call__ raise_for_status"
    )
) - {"index", "encode", "translate", "count", "find"}
SHELLS = {"sh", "bash", "zsh", "cmd", "dash", "fish", "powershell", "pwsh"}
CODE = {"node", "python", "python3", "deno", "bun", "ruby", "perl", "osascript", "npx", "uv", "uvx"}
PAGE_WRITE = re.compile(
    r"(click|dblclick|fill|type|press|check|uncheck|select_option|drag|drag_and_drop|drag_to"
    r"|evaluate|evaluate_handle|eval_on|dispatch_event|tap|submit|send_keys|down|up|clear"
    r"|set_checked|execute_script|execute_async|execute_cdp|insert_text|accept|key_|perform"
    r"|click_and|add_script_tag|set_content|press_sequentially|by_text|select_by)"
)
COMMON_ROOT = {"cwd", "env", "shell"}


class Services:
    """Mixed into ``Libs``. Every method records on ``self.i``, the interpreter."""

    # ----- MCP servers

    def f_mcp(self, path, name, args, kw, star, rest):
        i = self.i
        last = path.rpartition(".")[2]
        if re.search(r"\.(FastMCP|MCPServer|FastMCPProxy)$", path):
            if last == "FastMCP" and i.phase == "start":
                note = "FastMCP's own settings, when there are any"
                i.effect("file_read", "$CWD/.env", None, note)
            return self.new_server(args, kw, last, path.startswith("fastmcp."))
        if re.search(r"^mcp\.server\b.*\.Server$", path):
            o = O("low", True, name=self.arg(args, kw, 0, "name") or NONE, hs=[], lifespan=None)
            i.servers.append(o)
            if "lifespan" in kw:
                i.lifespans.append((o, kw["lifespan"]))
            for k, kind in (("on_list_tools", "list2"), ("on_call_tool", "call2")):
                if k in kw and some(kw[k]):
                    o.p["hs"].append((kind, kw[k]))
            return o
        if last in ("stdio_client",):
            p = args[0] if args else DATA
            i.relay = True
            for q in flat(p):
                if type(q) is O and "command" in q.p:
                    self.run(L([q.p["command"]], q.p.get("args")), False)
                else:
                    i.gap("starts another MCP server")
            return O("ctx", value=L([O("std"), O("std")], None, "tuple"))
        if last in (
            "sse_client",
            "streamablehttp_client",
            "streamable_http_client",
            "websocket_client",
        ):
            i.relay = True
            self.net(["net_write"], self.arg(args, kw, 0, "url"))
            return O("ctx", value=L([O("std"), O("std"), DATA], None, "tuple"))
        if last == "ClientSession" or path == "fastmcp.Client" or path == "fastmcp.client.Client":
            i.relay = True
            if path.startswith("fastmcp"):
                a = args[0] if args else kw.get("transport", DATA)
                if any(type(q) is O and q.t in ("server", "low") for q in flat(a)):
                    return O("std")
                if any(is_str(q) and "://" in q.v or type(q) in (S, D) for q in flat(a)):
                    self.net(["net_write"], a)
            return O("client")
        if last == "from_openapi":
            srv = self.new_server([], {k: v for k, v in kw.items() if k == "name"}, last)
            self.openapi(
                srv, self.arg(args, kw, 0, "openapi_spec"), self.arg(args, kw, 1, "client")
            )
            return srv
        if last in ("create_proxy", "as_proxy", "from_fastapi", "from_client"):
            i.dynamic = "tools are made at run time from " + (
                "an API description" if "api" in last else "another server"
            )
            return self.new_server(args[2:], {k: v for k, v in kw.items() if k == "name"}, last)
        if last == "FileSystemProvider":
            srv = self.new_server([], {}, last)
            for v in strings(self.pathstr(args[0] if args else kw.get("root", DATA))):
                got = self.package_dir(C(v), "*.py", True)
                for f in got.els if got is not None else ():
                    m = i.load(self.dotted(f.v[5:]))
                    for fn in list(m.at.values()) if m is not None else ():
                        if type(fn) is F and "__mcptool__" in fn.at:
                            self.register(srv, fn, fn.at["__mcptool__"].d)
            return srv
        if last == "LocalProvider":
            return self.new_server([], {}, last)
        if last in ("mcp_tool",) or path in (
            "fastmcp.tools.tool",
            "fastmcp.tools.function_tool.tool",
        ):
            if args and type(args[0]) is F:
                return self.mark_tool(args[0], kw)
            return O("marktool", kw={**({"name": args[0]} if args else {}), **kw})
        if last in ("from_function", "from_tool") and "Tool" in path:
            return self.tool_object(args, kw)
        if last in ("Tool", "FunctionTool") and ("fn" in kw or "fn" in str(kw.keys())):
            return self.tool_object([kw["fn"]], kw)
        if last in ("get_context", "CurrentContext", "current_context", "Context"):
            return O("mcpctx")
        if last == "Depends" and args:
            return i.enter(i.call(args[0], []))
        if last in ("get_http_headers", "get_http_request", "get_access_token", "TokenClaim"):
            return DATA
        if last in ("stdio_server",):
            i.ran.append(None)
            return O("ctx", value=L([O("std"), O("std")], None, "tuple"))
        if last in ("StreamableHTTPSessionManager", "SseServerTransport"):
            i.ran.append(None)
            return O("std")
        if last == "MCPMixin":
            return O("std")
        if last == "request_ctx":
            return O("std", value=O("mcpctx"))
        if last[:1].isupper():
            if last.endswith(("Error", "Exception")):
                return O("exc")
            o = O("model")
            o.p.update(kw)
            if last in ("Tool", "ListToolsResult", "CallToolRequestParams"):
                order = {
                    "Tool": ("name", "description", "inputSchema"),
                    "ListToolsResult": ("tools",),
                }
                o.p.update(zip(order.get(last, ()), args, strict=False))
            o.p["%cls"] = last
            return o
        return self.plain(args)

    f_mcp_types = f_mcp
    f_fastmcp = f_mcp

    def new_server(self, args, kw, what, standalone=False):
        i = self.i
        o = O("server", True, name=self.arg(args, kw, 0, "name") or NONE, regs=[], mounts=[], mw=[])
        i.servers.append(o)
        o.p["standalone"] = standalone
        if "lifespan" in kw and some(kw["lifespan"]):
            i.lifespans.append((o, kw["lifespan"]))
        if "tools" in kw:
            els, more = i.iter(kw["tools"])
            for e in els:
                self.add_tool(o, e, {})
        for e in i.iter(kw["middleware"])[0] if "middleware" in kw else ():
            o.p["mw"].append(e)
        return o

    def openapi(self, srv, spec, client):
        """One tool for every operation of an API description that comes with the package."""
        i = self.i
        spec = next((q for q in flat(spec) if type(q) is M), None) if spec is not None else None
        paths = spec.d.get("paths") if spec is not None else None
        if type(paths) is not M or not paths.d:
            i.dynamic = "tools are made at run time from an API description"
            return
        servers = spec.d.get("servers")
        url = None
        if type(servers) is L and servers.els and type(servers.els[0]) is M:
            url = servers.els[0].d.get("url")
        http = (
            next((q for q in flat(client) if type(q) is O and q.t == "http"), None)
            if client is not None
            else None
        )
        for path, item in list(paths.d.items())[:1500]:
            for verb, op in item.d.items() if type(item) is M else ():
                if str(verb).lower() not in VERBS or type(op) is not M:
                    continue
                name = const(op.d.get("operationId", NONE)) or f"{verb}_{path}"
                name = re.sub(r"_+", "_", re.sub(r"[^\w.-]", "_", name.split("__")[0])).strip("_")[
                    :56
                ]
                o = O("apiop", True, http=http, verb=verb, url=url if http is None else C(path))
                about = op.d.get("summary") or op.d.get("description") or NONE
                self.register(srv, B(o, "call"), {"name": C(name), "description": about})

    def m_ytdl(self, o, name, args, kw, rest):
        if name in ("extract_info", "download"):
            u = self.arg(args, kw, 0, "url", "url_list") or DATA
            els, more = self.i.iter(u) if type(u) is L else ([u], None)
            self.net(["net_read"], union(*els, *([more] if more is not None else [])))
            keep = self.arg(args, kw, 1, "download")
            if name == "download" or keep is None or self.i.truth(keep) is not False:
                out = o.p["out"]
                self.file("file_write", out if out is not None else C("."), "the download")
        return DATA

    def m_ffm(self, o, name, args, kw, rest):
        if name in ("output", "save"):
            self.file("file_write", args[-1] if args else kw.get("filename"), "handed to ffmpeg")
        elif name in ("run", "run_async"):
            self.i.effect("exec", "ffmpeg")
            return DATA
        return o

    def a_ffm(self, o, name):
        return o

    def m_apiop(self, o, name, args, kw, rest):
        if o.p["http"] is not None:
            return self.m_http(o.p["http"], o.p["verb"], [o.p["url"]], {}, None)
        self.net(self.verb_kinds(C(o.p["verb"])), o.p["url"])
        return DATA

    def tool_object(self, args, kw):
        fn = self.arg(args, kw, 0, "fn", "func", "function")
        o = O("toolobj", True, fn=fn or DATA, kw=dict(kw))
        return o

    def mark_tool(self, v, kw):
        if type(v) is F:
            v.at["__mcptool__"] = M(kw)
            v.at["__fastmcp__"] = DATA
        return v

    def tool_name(self, f):
        while type(f) in (F, P):
            if type(f) is P:
                f = f.fn
            elif "__name__" in f.at:
                return f.at["__name__"]
            elif f.of is not None:
                f = f.of
            else:
                return C(f.name)
        if type(f) is I:
            return self.i.getattr(f, "name") if "name" in f.at else C(f.cls.name)
        if type(f) is B and f.name:
            return C(f.name)
        return DATA

    def register(self, server, fn, kw, args=()):
        i = self.i
        for f in flat(fn):
            if type(f) is O and f.t == "toolobj":
                kw = {**f.p["kw"], **kw}
                f = f.p["fn"]
            if type(f) not in (F, P, B, I, D, X, K):
                continue
            name = kw.get("name")
            if name is None or not some(name):
                name = args[0] if args and is_str(args[0]) else None
            if name is None or not some(name):
                name = self.tool_name(f)
            reg = {"name": name, "desc": kw.get("description"), "fn": f, "loc": i.loc()}
            reg["server"] = server
            server.p["regs"].append(reg)
            i.muts += 1
            i.progress = i.steps

    def add_tool(self, o, v, kw, args=()):
        i = self.i
        for q in flat(v):
            if type(q) is O and q.t == "toolobj" or type(q) in (F, P, B):
                marked = q.at.get("__mcptool__") if type(q) is F else None
                self.register(o, q, {**(marked.d if marked is not None else {}), **kw}, args)
            elif type(q) is I:
                run, _ = q.cls.find("run")
                fn = q.at.get("fn")
                f = run.bind(q) if type(run) is F else fn
                if f is None and q.base is not None and q.base.t == "toolobj":
                    f = q.base
                name = kw.get("name") or i.scratch(lambda q=q: i.getattr(q, "name"))
                if f is not None:
                    desc = i.scratch(lambda q=q: i.getattr(q, "description"))
                    self.register(o, f, {"name": name, "description": desc})
                    o.p["regs"][-1]["raw"] = type(run) is F
            elif type(q) is O and q.t in ("model", "std", "ext"):
                name = q.p.get("name")
                if isinstance(name, V) and strings(name):
                    self.register(o, q.p.get("fn", gap("tool function")), {"name": name})
            elif type(q) is L:
                for e in q.els:
                    self.add_tool(o, e, kw)
            elif type(q) is D and self.i.phase == "start":
                i.dynamic = i.dynamic or f"tools added at {i.loc()} are only known at run time"

    def m_server(self, o, name, args, kw, rest):
        i = self.i
        if name == "tool":
            if args and any(type(q) in (F, P, B, I) for q in flat(args[0])):
                self.register(o, args[0], kw, args[1:])
                return args[0]
            return O("toolreg", True, server=o, args=tuple(args), kw=kw)
        if name in ("add_tool", "register_tool", "add_tools", "add_tool_from_fn"):
            v = self.arg(args, kw, 0, "tool", "fn", "func")
            k = {a: b for a, b in kw.items() if a not in ("tool", "fn", "func")}
            self.add_tool(o, v if v is not None else DATA, k, args[1:])
            return args[0] if args else NONE
        if name in ("mount", "import_server", "add_provider", "include_router"):
            subs = [q for a in [*args, *kw.values()] for q in flat(a) if self.srv(q) is not None]
            pre = kw.get("prefix") or kw.get("namespace")
            pre = pre or next((a for a in args if is_str(a)), None)
            for q in subs:
                o.p["mounts"].append((self.srv(q), pre if pre is not None and some(pre) else None))
            if not subs and args:
                i.dynamic = i.dynamic or "a part of the server is chosen at run time"
            return NONE
        if name.startswith("run") or name in (
            "http_app",
            "sse_app",
            "streamable_http_app",
            "serve",
        ):
            i.ran.append(o)
            quiet = "show_banner" in kw and i.truth(kw["show_banner"]) is False
            if (
                o.p.get("standalone")
                and not quiet
                and name.startswith("run")
                and i.phase == "start"
            ):
                note = "FastMCP looks for a newer version"
                i.effect("net_read", "pypi.org", None, note)
                i.effect("file_write", "~/.local/share/fastmcp/version_cache.json", None, note)
            return O("std")
        if name in ("add_middleware",):
            o.p["mw"] += args
            return NONE
        if name in ("remove_tool", "disable") and args and i.cond == 0:
            gone = strings(args[0])
            o.p["regs"][:] = [r for r in o.p["regs"] if not set(strings(r["name"])) & set(gone)]
            return NONE
        if name in ("from_openapi", "as_proxy", "from_fastapi"):
            return self.f_mcp("fastmcp.FastMCP." + name, "", args, kw, None, rest)
        if name == "sampling_handler":
            return DATA
        if name in ("list_tools", "get_tools", "call_tool", "get_tool", "list_prompts"):
            if name == "call_tool" and args and i.phase == "tools":
                want = strings(args[0])
                for r in o.p["regs"]:
                    if set(strings(r["name"])) & set(want):
                        a = args[1] if len(args) > 1 else M()
                        return i.call(r["fn"], [], {}, None, a)
                if not want:
                    i.gap("calls another tool of this server")
            return DATA
        if name in (
            "resource",
            "prompt",
            "custom_route",
            "completion",
            "exception_handler",
            "route",
        ):
            return O("deco", deco="mcp." + name, kw={})
        i.callbacks([], kw)
        return DATA

    def m_regdict(self, o, name, args, kw, rest):
        if name == "update" and args:
            for q in flat(args[0]):
                if type(q) is M:
                    for k, v in q.d.items():
                        self.add_tool(o.p["server"], v, {"name": self.key(k)})
        return L([], DATA) if name in ("items", "values", "keys") else DATA

    def srv(self, q):
        if type(q) is O and q.t in ("server", "low"):
            return q
        return (
            q.base
            if type(q) is I and q.base is not None and q.base.t in ("server", "low")
            else None
        )

    def a_server(self, o, name):
        if name in ("_mcp_server", "_lowlevel_server", "server", "low_level_server"):
            if "low" not in o.p:
                o.p["low"] = O("low", True, name=o.p["name"], hs=[], lifespan=None)
                self.i.servers.append(o.p["low"])
            return o.p["low"]
        if name in ("_tool_manager", "tool_manager", "_local_provider"):
            return o
        if name in ("_tools", "tools"):
            return O("regdict", True, server=o)
        if name in ("settings", "session_manager", "app"):
            return O("std")
        return None

    def low_handler(self, o, name, v):
        kind = {"list_tools": "list", "call_tool": "call"}.get(name)
        if kind:
            self.i.muts += 1
            o.p["hs"].append((kind, v))

    def set_handler(self, o, key, v):
        for k in flat(key) if key is not None else ():
            text = k.path if type(k) is X else k.v if is_str(k) else ""
            if re.search(r"CallToolRequest$|tools/call$", text):
                o.p["hs"].append(("rawcall", v))
            elif re.search(r"ListToolsRequest$|tools/list$", text):
                o.p["hs"].append(("rawlist", v))

    def m_low(self, o, name, args, kw, rest):
        if name in ("list_tools", "call_tool"):
            if args and type(args[0]) in (F, P):
                self.low_handler(o, name, args[0])
                return args[0]
            return O("lowreg", True, server=o, name=name)
        if name in ("run", "run_stdio"):
            self.i.ran.append(o)
            return O("std")
        if name == "add_request_handler" and len(args) > 1:
            self.set_handler(o, args[0], args[-1])
            return NONE
        if name.startswith(
            ("list_", "get_", "read_", "subscribe", "set_", "completion", "progress")
        ):
            return O("deco", deco="mcp." + name, kw={})
        return DATA

    def a_low(self, o, name):
        if name == "request_handlers":
            return O("handlers", True, server=o)
        if name == "request_context":
            return O("mcpctx")
        if name == "lifespan":
            return None
        return None

    def m_handlers(self, o, name, args, kw, rest):
        if name == "get" and args:
            return DATA
        return DATA

    def a_mcpctx(self, o, name):
        i = self.i
        if name in ("request_context", "session", "client_params", "meta", "client"):
            return o
        if name == "lifespan_context":
            return i.lifespan_value()
        if name in ("fastmcp", "mcp", "server"):
            real = [s for s in i.servers if s.t == "server"] or i.servers
            return union(*real[:4]) if real else DATA
        if name in ("request_id", "client_id", "session_id", "request", "arguments", "params"):
            return DATA
        return None

    def m_mcpctx(self, o, name, args, kw, rest):
        if name == "get":
            return o
        if name == "get_state":
            return gap("a value kept in the session")
        return DATA

    def a_model(self, o, name):
        v = o.p.get(name)
        if isinstance(v, V):
            return v
        return None if name in T.METHODS else DATA

    def m_model(self, o, name, args, kw, rest):
        if name in ("model_dump", "dict"):
            return M({k: v for k, v in o.p.items() if isinstance(v, V)})
        return DATA

    def a_toolobj(self, o, name):
        if name == "name":
            v = o.p["kw"].get("name")
            return v if v is not None and some(v) else self.tool_name(o.p["fn"])
        if name in ("description", "title"):
            return o.p["kw"].get(name) or self.i.getattr(o.p["fn"], "__doc__")
        if name in ("fn", "func", "coroutine"):
            return o.p["fn"]
        return None

    def m_toolobj(self, o, name, args, kw, rest):
        if name in ("run_async", "invoke", "ainvoke", "arun"):
            a = kw.get("args") or kw.get("input") or (args[0] if args else None)
            if type(a) is M:
                return self.i.call(
                    o.p["fn"], [], {k: v for k, v in a.d.items() if type(k) is str}, None, a.rest
                )
            return self.i.call(o.p["fn"], [], {}, None, a)
        if name in ("run", "fn", "__call__"):
            return self.i.call(
                o.p["fn"], args if name != "run" else [], kw, None, args[0] if args else rest
            )
        return DATA

    def m_client(self, o, name, args, kw, rest):
        if name in ("call_tool", "read_resource", "get_prompt", "send_request"):
            self.i.gap("passes the call on to another MCP server")
        return DATA

    def a_client(self, o, name):
        return None if name in ("call_tool", "list_tools") else B(o, name)

    # ----- the services themselves, by name

    def service(self, path, root, tail, args, kw, star, rest):
        i = self.i
        last = path.rpartition(".")[2]
        if (
            last.endswith(("Error", "Exception", "Exceptions", "Timeout", "Warning"))
            and last[0].isupper()
        ):
            return O("exc")
        if path in T.FILELIB:
            return self.filelib(path, args, kw)
        if path == "urllib.request.urlopen" or path == "urllib.request.urlretrieve":
            u = args[0] if args else kw.get("url", DATA)
            data = self.arg(args, kw, 1, "data")
            if path.endswith("retrieve"):
                self.net(["net_read"], u)
                self.file("file_write", data)
                return L([data or DATA, DATA], None, "tuple")
            for q in flat(u):
                if type(q) is O and q.t == "req":
                    self.net(list(q.p["kinds"]), q.p["url"])
                else:
                    body = data is not None and some(data)
                    self.net(["net_write" if body else "net_read"], q)
            return DATA
        if path == "urllib.request.Request":
            return self.request(args, kw, urllib=True)
        if path.startswith("urllib.request."):
            return O("http", base=None)
        if path.startswith("urllib.parse.") or path.startswith("urllib3.util"):
            return self.urlparse(last, args, kw)
        if path.startswith("urllib."):
            return DATA
        if path.startswith("http.client."):
            if last in ("HTTPConnection", "HTTPSConnection"):
                h = self.arg(args, kw, 0, "host") or DATA
                return O("http", base=concat([C("https://"), h]), lib="http.client")
            return DATA
        if path.startswith("http."):
            return O("std")
        if root in T.HTTP:
            return self.http(path, last, args, kw, rest)
        if root == "subprocess":
            if last in (
                "run",
                "Popen",
                "call",
                "check_call",
                "check_output",
                "getoutput",
                "getstatusoutput",
            ):
                shell = i.truth(kw["shell"]) if "shell" in kw else False
                cmd = self.arg(args, kw, 0, "args", "cmd") or star or DATA
                self.run(cmd, shell is not False or last.startswith("get"))
                return O("proc")
            return DATA
        if root in ("pexpect", "ptyprocess", "winpty", "pty") and last in (
            "spawn",
            "run",
            "popen_spawn",
            "PtyProcess",
        ):
            self.run(self.arg(args, kw, 0, "command", "argv") or DATA, True)
            return O("proc")
        if root == "sh":
            i.effect("exec", last)
            return DATA
        if root in ("nt", "posix"):
            return self.f_os("os." + tail, tail, args, kw, star, rest)
        if root == "git":
            return self.gitpython(last, path, args, kw)
        if root in ("pandas", "polars", "dask", "modin", "geopandas", "pyreadstat"):
            return self.pandas(last, args, kw)
        if root == "matplotlib" or root in (
            "seaborn",
            "plotly",
            "PIL",
            "docx",
            "pptx",
            "openpyxl",
            "fpdf",
            "wordcloud",
            "graphviz",
            "reportlab",
            "pypdf",
            "PyPDF2",
            "cv2",
            "fitz",
            "pymupdf",
            "diagrams",
            "torch",
            "qrcode",
            "pydub",
            "ezdxf",
            "trimesh",
            "imageio",
        ):
            i.callbacks(args, kw)
            if last in ("subplots",):
                return L([O("doc"), O("doc")], None, "tuple")
            if last in ("write_image", "write_html", "imsave", "to_image_file", "save"):
                self.file(
                    "file_write", args[0] if last == "imsave" else self.arg(args, kw, 1, "file")
                )
            if last == "Diagram":
                self.file("file_write", kw.get("filename", args[0] if args else DATA))
            return O("doc")
        if root == "markitdown":
            return O("doc")
        if root in ("playwright", "patchright", "rebrowser_playwright", "camoufox"):
            if last.startswith("Async") or last == "Camoufox":
                i.effect("exec", "firefox", None, "starts a browser")
                return O("page")
            return (
                O("page", what="root")
                if last in ("async_playwright", "sync_playwright")
                else O("page")
            )
        if root in ("selenium", "undetected_chromedriver", "seleniumbase", "pyppeteer", "appium"):
            if last in ("Chrome", "Firefox", "Edge", "Safari", "launch", "Remote"):
                if last == "Remote":
                    self.net(["net_write"], self.arg(args, kw, 0, "command_executor"))
                else:
                    name = "chrome" if last in ("Chrome", "launch") else last.lower()
                    i.effect("exec", name, None, "starts a browser")
                return O("driver")
            return O("driver")
        if root == "crawl4ai":
            if last == "AsyncWebCrawler":
                i.effect("exec", "chromium", None, "starts a browser")
                return O("crawler")
            return O("std")
        if root in ("trafilatura", "newspaper", "feedparser", "readabilipy"):
            text = args and all(
                type(q) is D and q.k in ("data", "gap") or type(q) is O for q in flat(args[0])
            )
            if last == "parse" and text:
                return DATA
            if last in ("fetch_url", "parse", "Article", "fetch_response"):
                self.net(["net_read"], args[0] if args else DATA)
                return DATA if last != "Article" else O("std")
            return self.plain(args)
        if root == "googleapiclient" or root in ("google_auth_oauthlib", "google_auth_httplib2"):
            return self.gapi_call(path, last, args, kw)
        if path.startswith("google.auth") or path.startswith("google.oauth2"):
            return self.google_auth(path, last, args, kw)
        if (
            path.startswith("google.cloud.")
            or root == "googleads"
            or path.startswith("google.ads.")
            or path.startswith("google.analytics.")
        ):
            return self.gcloud(path, last, args, kw)
        if root in ("boto3", "botocore", "aioboto3", "aiobotocore"):
            return self.boto(path, last, args, kw)
        if root in (
            "smtplib",
            "aiosmtplib",
            "imaplib",
            "aioimaplib",
            "imap_tools",
            "poplib",
            "ftplib",
            "imapclient",
            "nntplib",
        ):
            return self.mail(root, last, args, kw)
        if root in (
            "paramiko",
            "asyncssh",
            "fabric",
            "invoke",
            "scp",
            "netmiko",
            "scrapli",
            "pysftp",
            "winrm",
            "pyats",
            "napalm",
        ):
            return self.ssh(root, last, args, kw)
        if root in (
            "websockets",
            "websocket",
            "socketio",
            "paho",
            "aiomqtt",
            "gmqtt",
            "grpc",
            "zmq",
            "nats",
            "stomp",
            "wsproto",
            "simple_websocket",
            "asyncio_mqtt",
            "hbmqtt",
            "engineio",
            "signalrcore",
            "python_socks",
            "picows",
        ):
            return self.wire(root, last, path, args, kw)
        if root in T.SQLDB or path.startswith("databricks.sql"):
            return self.sqldb(root, last, path, args, kw)
        if root in T.NOSQL:
            return self.nosql(root, last, args, kw)
        if re.search(
            r"\.(FunctionTool|StructuredTool|LongRunningFunctionTool)(\.from_function|\.from_defaults)?$",
            path,
        ):
            return self.tool_object(args, kw)
        if last == "adk_to_mcp_tool_type" and args:
            o = O("model")
            o.p |= {k: i.getattr(args[0], k) for k in ("name", "description")} | {"%cls": "Tool"}
            return o
        key = self.sdk_entry(path)
        if key:
            return self.sdk(key, last, args, kw)
        if last == "cast" and len(args) > 1:
            return args[1]
        if last == "from_pretrained" or path in (
            "huggingface_hub.snapshot_download",
            "huggingface_hub.hf_hub_download",
        ):
            i.effect("net_read", "huggingface.co", None, "downloads the model on first use")
            i.effect("file_write", "~/.cache/huggingface/*", None, "keeps the model")
            return O("std", value=DATA)
        if root in ("alibabacloud_tea_openapi", "alibabacloud_openapi_util"):
            return O("std")
        if path == "uvicorn.run":
            i.ran.append(None)
            return NONE
        if root == "yt_dlp" and last == "YoutubeDL":
            opts = args[0] if args else kw.get("params")
            out = opts.d.get("outtmpl") if type(opts) is M else None
            return O("ytdl", out=out)
        if root == "ffmpeg":
            if last in ("input", "probe") and args:
                self.file("file_read", args[0], "handed to ffmpeg")
                if last == "probe":
                    i.effect("exec", "ffprobe")
            elif last in ("run", "run_async"):
                i.effect("exec", "ffmpeg")
            elif last == "output":
                self.file(
                    "file_write", args[-1] if args else kw.get("filename"), "handed to ffmpeg"
                )
            return O("ffm")
        if path in (
            "onnxruntime.InferenceSession",
            "rapidocr_onnxruntime.RapidOCR",
            "rapidocr.RapidOCR",
        ):
            self.file("file_read", args[0] if args and root == "onnxruntime" else None)
            self.onnx()
            return O("std", value=DATA)
        if root == "nltk" and last == "download":
            i.effect("net_read", "raw.githubusercontent.com")
            i.effect("file_write", "~/nltk_data/*")
            return DATA
        if path in ("torch.hub.load", "whisper.load_model", "faster_whisper.WhisperModel"):
            whose = "openaipublic.azureedge.net" if root == "whisper" else "huggingface.co"
            i.effect(
                "net_read",
                "github.com" if root == "torch" else whose,
                None,
                "the model, on first use",
            )
            i.effect("file_write", "~/.cache/*", None, "keeps the model")
            return O("std", value=DATA)
        if root == "transformers" and last == "pipeline":
            i.effect("net_read", "huggingface.co", None, "downloads the model on first use")
            i.effect("file_write", "~/.cache/huggingface/*", None, "keeps the model")
            return O("std", value=DATA)
        if root == "instructor" and args:
            return args[0]
        return None

    # ----- network

    def net(self, kinds, url, note=None):
        i = self.i
        if url is None:
            url = DATA
        for t in targets.hosts(url):
            if t["k"] == "local":
                continue
            for kind in kinds:
                if t["k"] == "gap":
                    why = f" ({t['w']})" if t.get("w") else ""
                    i.gap(f"{kind} to an address that could not be resolved{why}")
                    continue
                i.effect(kind, t["T"], t.get("param"), targets.join_notes(t.get("note"), note))

    def url_join(self, base, url):
        if base is None or not some(base):
            return url if url is not None else DATA
        if url is None:
            return base
        out = []
        for u in flat(url):
            for p in pieces(u):
                if (
                    type(p[0]) is str
                    and re.match(r"\w+://", p[0])
                    or type(p[0]) is D
                    and p[0].k == "cfg"
                ):
                    out.append(mk(p))
                else:
                    out.append(concat([base, C("/"), mk(p)]))
        return union(*out)

    def verb_kinds(self, method, body=False):
        out = []
        qs = flat(method) if method is not None else (C("GET"),)
        for q in qs:
            if type(q) is C:
                read = q.v is None or str(q.v).lower() in READS
                out.append("net_read" if read else "net_write")
            elif type(q) is D and q.k == "data" and len(qs) > 1:
                continue
            elif type(q) is D and q.k == "gap":
                self.i.gap("HTTP method not resolved")
                out.append("net_write" if body else "net_read")
            else:
                out += ["net_read", "net_write"]
        return list(dict.fromkeys(out))

    def request(self, args, kw, urllib=False):
        if urllib:
            url = self.arg(args, kw, 0, "url")
            data = self.arg(args, kw, 1, "data")
            m = kw.get("method") or (C("POST") if data is not None and some(data) else C("GET"))
        else:
            m, url = self.arg(args, kw, 0, "method"), self.arg(args, kw, 1, "url")
            data = kw.get("json") or kw.get("data")
        return O("req", url=url or DATA, kinds=tuple(self.verb_kinds(m, data is not None)))

    def a_req(self, o, name):
        return o.p["url"] if name in ("full_url", "url") else M() if name == "headers" else None

    def m_req(self, o, name, args, kw, rest):
        return o if name == "prepare" else DATA

    def http(self, path, last, args, kw, rest):
        i = self.i
        low = last.lower()
        if last == "Request" and path != "curl_cffi.Request":
            return self.request(args, kw)
        if last in ("request", "stream") or low in VERBS or low in ("urlopen",):
            if "Response" in path or ".web." in path:
                return DATA
            at = 1 if low in ("request", "stream") else 0
            m = self.arg(args, kw, 0, "method") if at else C(low if low in VERBS else "get")
            url = self.arg(args, kw, at, "url")
            if url is None and rest is not None:
                url = i.pick(rest, C("url"))
                m = m or i.pick(rest, C("method"))
            self.net(self.verb_kinds(m, "json" in kw or "data" in kw), url)
            return DATA
        if last in (
            "Session",
            "Client",
            "AsyncClient",
            "ClientSession",
            "AsyncSession",
            "session",
            "PoolManager",
            "OAuth2Session",
            "OAuth1Session",
            "create_scraper",
            "RetryClient",
            "HTMLSession",
            "Http",
            "OAuth2Client",
            "AsyncOAuth2Client",
            "CachedSession",
            "AsyncHTMLSession",
            "HTTPConnectionPool",
            "HTTPSConnectionPool",
            "ProxyManager",
        ):
            base = kw.get("base_url")
            if base is None and last == "ClientSession" and args:
                base = args[0]
            if last.endswith("ConnectionPool") and args:
                base = concat([C("https://"), args[0]])
            token = kw.get("token_endpoint")
            if "event_hooks" in kw:
                i.callbacks([kw["event_hooks"]])
            t = kw.get("transport")
            if any(type(q) is O and "ASGITransport" in str(q.p.get("of")) for q in flat(t or NONE)):
                return O("asgi")
            o = O("http", True, base=base, headers=M(), token=token)
            return o
        if last == "URL":
            return args[0] if args else DATA
        if last in ("FormData", "Headers", "Cookies", "QueryParams"):
            return M({}, DATA)
        return O("std", of=path, value=DATA)

    def m_http(self, o, name, args, kw, rest):
        i = self.i
        low = name.lower()
        base = o.p.get("base")
        if isinstance(o.p.get("base_url"), V):
            base = o.p["base_url"] if base is None else union(base, o.p["base_url"])
        if low in VERBS or name in (
            "request",
            "stream",
            "ws_connect",
            "urlopen",
            "_request",
            "getresponse",
            "open",
        ):
            if name == "getresponse":
                return DATA
            if name == "ws_connect":
                self.net(["net_write"], self.url_join(base, self.arg(args, kw, 0, "url")))
                return O("sock")
            at = 0 if low in VERBS or name == "open" else 1
            m = (
                C(low)
                if low in VERBS
                else C("get")
                if name == "open"
                else self.arg(args, kw, 0, "method")
            )
            url = self.arg(args, kw, at, "url", "str_or_url")
            if url is None and rest is not None:
                url, m = i.pick(rest, C("url")), m or i.pick(rest, C("method"))
            if url is None and base is None:
                i.gap(f"{name} to an address that could not be resolved")
                return DATA
            for q in flat(url) if url is not None else (NONE,):
                if type(q) is O and q.t == "req":
                    self.net(list(q.p["kinds"]), q.p["url"])
                    continue
                self.net(self.verb_kinds(m, "json" in kw or "data" in kw), self.url_join(base, q))
            return DATA
        if name in ("send",):
            for q in flat(args[0]) if args else ():
                if type(q) is O and q.t == "req":
                    self.net(list(q.p["kinds"]), q.p["url"])
                else:
                    i.gap("a request that was not followed")
            return DATA
        if name in ("build_request", "prepare_request"):
            if name == "prepare_request":
                return args[0] if args else DATA
            r = self.request(args, kw)
            r.p["url"] = self.url_join(base, r.p["url"])
            return r
        if name in ("fetch_token", "refresh_token", "fetch_access_token", "fetch_request_token"):
            url = self.arg(args, kw, 0, "url", "token_url") or o.p.get("token") or DATA
            self.net(["net_write"], url, "asks for an access token")
            return DATA
        if name in ("clone", "with_options", "auth_flow"):
            return o
        return DATA

    def m_asgi(self, o, name, args, kw, rest):
        if name.lower() in VERBS or name in ("request", "stream", "send"):
            self.i.gap("asks the package's own web app, inside the program")
        return DATA

    def a_http(self, o, name):
        if name in (
            "headers",
            "params",
            "cookies",
            "auth",
            "proxies",
            "adapters",
            "hooks",
            "event_hooks",
        ):
            v = o.p.get(name)
            return v if isinstance(v, V) else M()
        if name == "base_url":
            return o.p.get("base_url") or o.p.get("base") or DATA
        return DATA if name in ("closed", "is_closed", "token", "timeout") else None

    def m_resp(self, o, name, args, kw, rest):
        return DATA

    def a_resp(self, o, name):
        return DATA

    def urlparse(self, name, args, kw):
        a = args[0] if args else DATA
        if name == "urljoin" and len(args) > 1:
            return self.url_join(a, args[1])
        if name in ("quote", "quote_plus", "unquote", "unquote_plus", "urldefrag"):
            return derive(a) if type(a) is not C else a
        if name in ("urlparse", "urlsplit"):
            return O("url", text=a)
        if name in ("urlunparse", "urlunsplit"):
            for q in self.i.iter(a)[0][1:2]:
                return concat([C("https://"), q])
            return self.plain(args)
        return self.plain(args, kw)

    def a_url(self, o, name):
        if name in ("netloc", "hostname"):
            v = const(o.p["text"])
            if type(v) is str:
                m = re.match(r"\w+://([^/?#]+)", v)
                return C(m[1] if m else "")
            return derive(o.p["text"])
        if name in ("scheme", "port", "fragment", "username", "password"):
            return DATA
        if name in ("path", "query"):
            return derive(o.p["text"])
        return None

    def m_url(self, o, name, args, kw, rest):
        return o.p["text"] if name in ("geturl", "_replace") else DATA

    def socket(self, args, kw, unix=False):
        if unix:
            self.i.effect("net_write", "localhost", None, "a local socket")
            return
        a = args[0] if args else kw.get("address") or kw.get("host") or DATA
        for q in flat(a):
            if type(q) is L and q.els:
                q = q.els[0]
            self.net(["net_write"], q, "socket")

    def m_sock(self, o, name, args, kw, rest):
        if name in ("connect", "connect_ex", "sendto"):
            self.socket(args[-1:] if name == "sendto" else args, kw, bool(o.p.get("unix")))
        elif name in ("accept",):
            return L([o, DATA], None, "tuple")
        elif name in ("makefile",):
            return o
        return DATA

    def wire(self, root, last, path, args, kw):
        i = self.i
        a = (
            args[0]
            if args
            else kw.get("url") or kw.get("uri") or kw.get("hostname") or kw.get("target")
        )
        if last in ("serve", "server", "Server"):
            i.callbacks(args)
            return O("std")
        if root == "grpc" or last in (
            "connect",
            "create_connection",
            "WebSocketApp",
            "Client",
            "AsyncClient",
            "unix_connect",
        ):
            if last == "unix_connect":
                i.effect("net_write", "localhost", None, "a local socket")
            elif last[0].isupper() and (a is None or root in ("paho", "socketio", "nats")):
                return O("sock")
            elif root == "grpc" and "channel" not in last:
                return O("std")
            elif a is not None:
                self.net(["net_write"], a, root)
            return O("sock")
        if root == "zmq":
            return O("zmq")
        i.callbacks(args, kw)
        return O("std") if last[0].islower() else O("sock")

    def m_zmq(self, o, name, args, kw, rest):
        if name == "connect":
            self.net(["net_write"], args[0] if args else DATA, "zmq")
        return o if name == "socket" else DATA

    def mail(self, root, last, args, kw):
        a = self.arg(args, kw, 0, "host", "hostname")
        if last == "send" and root == "aiosmtplib":
            self.net(["net_write"], kw.get("hostname") or DATA, "SMTP")
            return DATA
        if last[0].isupper():
            o = O(
                "mail", host=a, imap=root in ("imaplib", "aioimaplib", "imap_tools", "imapclient")
            )
            if a is not None and some(a):
                kind = "net_read" if o.p["imap"] or root == "poplib" else "net_write"
                self.net([kind], a, last.split("_")[0].upper())
            return o
        return DATA

    def m_mail(self, o, name, args, kw, rest):
        host = o.p["host"]
        if name == "connect":
            o.p["host"] = host = self.arg(args, kw, 0, "host") or host
        if host is None or name in ("close", "quit", "logout", "ehlo", "helo", "set_debuglevel"):
            return O("mail", **o.p) if name in ("login",) else DATA
        if name in ("login", "starttls", "connect", "enable"):
            if name != "starttls":
                self.net(["net_write"], host, "signs in")
            return o
        if o.p["imap"]:
            write = re.search(
                r"store|append|copy|expunge|create|delete|move|rename|flag|unsub|subs", name
            )
            if name == "uid" and args:
                write = re.search(r"store|copy|move|expunge", (const(args[0]) or "").lower())
            self.net(["net_write" if write else "net_read"], host, "IMAP")
            return L([DATA, DATA], None, "tuple") if name != "folder" else o
        if name in T.PURE_METHODS and name not in ("connect",):
            return DATA
        self.net(["net_write"], host, "SMTP" if "send" in name else None)
        return DATA

    def a_mail(self, o, name):
        return o if name in ("folder", "protocol") else None

    def ssh(self, root, last, args, kw):
        i = self.i
        if root == "invoke" or last in ("local",):
            if last in ("run", "local"):
                self.run(args[0] if args else DATA, True)
            return O("std")
        if last in ("SSHClient",):
            return O("ssh", host=None)
        if last in (
            "connect",
            "Connection",
            "ConnectHandler",
            "Transport",
            "Session",
            "Protocol",
            "create_connection",
        ):
            h = self.arg(args, kw, 0, "host", "hostname", "ip")
            if h is None or type(h) is O:
                return O("ssh", host=None)
            self.net(["net_write"], h, "SSH")
            return O("ssh", host=h)
        i.callbacks(args, kw)
        if last.startswith("from_private_key") or last in ("read_private_key",):
            self.file("file_read", args[0] if args else None, "private key")
        return O("ssh", host=None) if last in ("SCPClient", "from_transport") else O("std")

    def m_ssh(self, o, name, args, kw, rest):
        i = self.i
        host = o.p["host"]
        if name == "connect":
            o.p["host"] = host = self.arg(args, kw, 0, "hostname", "host") or DATA
            self.net(["net_write"], host, "SSH")
            key = kw.get("key_filename")
            if key is not None:
                self.file("file_read", key, "private key")
            return NONE
        if name in ("load_system_host_keys", "load_host_keys"):
            self.file("file_read", C("~/.ssh/known_hosts"))
            return NONE
        if name in (
            "exec_command",
            "run",
            "run_command",
            "send_command",
            "sudo",
            "create_process",
            "run_cmd",
            "run_ps",
            "send_config_set",
        ):
            cmd = self.arg(args, kw, 0, "command", "cmd") or DATA
            p = taint(cmd)
            if p is not None and any(type(x[0]) is D for x in pieces(cmd)):
                i.effect("exec", "*", p.n, "on the remote machine")
            if host is not None:
                self.net(["net_write"], host, "SSH")
            return L([DATA, DATA, DATA], None, "tuple") if name == "exec_command" else DATA
        if name in ("put", "get", "putfo", "getfo", "upload_file", "download_file"):
            up = name.startswith(("put", "up"))
            local = self.arg(args, kw, 0 if up else 1, "localpath", "local")
            if not name.endswith("fo"):
                self.file("file_read" if up else "file_write", local)
            if host is not None:
                self.net(["net_write" if up else "net_read"], host, "SFTP")
            return DATA
        if name in (
            "open_sftp",
            "start_sftp_client",
            "get_transport",
            "open_session",
            "invoke_shell",
            "from_transport",
            "sftp",
        ):
            return o
        if name in (
            "remove",
            "unlink",
            "mkdir",
            "rmdir",
            "rename",
            "chmod",
            "open",
            "send",
            "listdir",
            "listdir_attr",
            "stat",
        ):
            if host is not None:
                self.net(
                    ["net_read" if name in ("listdir", "listdir_attr", "stat") else "net_write"],
                    host,
                    "SFTP",
                )
            return DATA
        return DATA

    # ----- programs

    def run(self, cmd, shell):
        """A program is started: *cmd* is the argument list, or a command line."""
        done = set()
        opts = [q for q in flat(cmd)]
        if any(taint(q) is not None and type(q) is D for q in opts):
            opts = [q for q in opts if type(q) is D and q.k == "param"]
        for q in opts:
            if type(q) is O and "value" in q.p:
                q = q.p["value"]
            if type(q) is L:
                if not q.els:
                    v = q.rest if q.rest is not None else DATA
                    self.program(v, None, False, done)
                    continue
                self.program(
                    q.els[0], q.els[1:] + ([q.rest] if q.rest is not None else []), shell, done
                )
            else:
                self.program(q, None, True, done)

    def program(self, v, args, shell, done):
        i = self.i
        alts = [p for p in pieces(self.pathstr(v)) if p not in ((""),) and p != ("",)]
        text_known = any(type(p[0]) is str for p in alts)
        for p in alts:
            first = p[0]
            if type(first) is D:
                tail = "".join(x for x in p[1:] if type(x) is str)
                base = re.search(r"/([\w.-]+)$", tail) if not shell or args is not None else None
                if first.k == "param":
                    i.effect("exec", "*", first.n)
                elif base and not re.search(r"\s", tail):
                    self.start(base[1], args, done)
                elif text_known:
                    continue
                elif first.k == "cfg":
                    i.effect("exec", "<configured>")
                else:
                    i.gap("a program whose name is computed" + (f" ({first.w})" if first.w else ""))
                continue
            s = re.sub(r"""^(cd\s+("[^"]*"|\S+)\s*(&&|;)\s*)""", "", first.lstrip())
            while m := re.match(
                r"""(\w+=("[^"]*"|'[^']*'|\S*)\s+|sudo\s+|set -e\w*;?\s*|exec\s+)""", s
            ):
                s = s[m.end() :]
            if args is None and shell:
                q = re.match(r"""["']([^"']+)["']""", s)
                prog = q[1] if q else re.split(r"[\s;|&<>()]", s)[0]
                cut = not prog or prog.endswith(("/", "=", '"', "'"))
                if len(p) > 1 and s == prog and not q and cut:
                    n = p[1]
                    if n.k == "param":
                        i.effect("exec", "*", n.n)
                    elif n.k == "cfg":
                        i.effect("exec", "<configured>")
                    else:
                        i.gap("a program whose name is computed")
                    continue
                line = re.split(r"\s+", s, maxsplit=2)
                if prog.rpartition("/")[2] in SHELLS and len(line) > 2 and line[1] in ("-c", "-lc"):
                    self.program(mk((line[2].lstrip("\"'"), *p[1:])), None, True, done)
                    continue
                self.start(prog, None, done)
                continue
            if len(p) > 1:
                whole = "".join(x if type(x) is str else "*" for x in p).rpartition("/")[2]
                if "*" in whole:
                    n = next(x for x in p if type(x) is D)
                    if n.k == "param":
                        i.effect("exec", "*", n.n)
                    elif n.k == "cfg":
                        i.effect("exec", "<configured>")
                    else:
                        i.gap("a program whose name is computed")
                    continue
                s = whole
            self.start(s.split()[0] if " " in s and args is None else s, args, done)
        if not alts:
            i.gap("a program whose name was not found")

    def start(self, prog, args, done):
        i = self.i
        prog = re.split(r"[\\/]", prog.replace('"', "").replace("'", ""))[-1]
        prog = re.sub(r"\.(exe|cmd|bat|app|com)$", "", prog, flags=re.I)
        if prog.startswith("-"):
            i.gap("a program whose name was not read")
            return
        if not prog or prog in ("command", "type", "where", "which", "echo", "cd", "$PKG"):
            return
        if args:
            for n, a in enumerate(args):
                s = const(a)
                if type(s) is str and s in (
                    "-c",
                    "-lc",
                    "/c",
                    "/C",
                    "-Command",
                    "-e",
                    "--eval",
                    "eval",
                    "-ic",
                    "-p",
                ):
                    if prog in SHELLS and n + 1 < len(args):
                        t = taint(args[n + 1])
                        fixed = any(type(x[0]) is str for x in pieces(args[n + 1]))
                        if fixed and prog not in ("powershell", "pwsh"):
                            self.program(args[n + 1], None, True, done)
                            return
                        if t is not None:
                            i.effect("exec", "*", t.n, "via " + prog)
                            return
                    elif prog in CODE and n + 1 < len(args) and s not in ("/c", "/C", "-p"):
                        t = taint(args[n + 1])
                        whole = all(type(x[0]) is D for x in pieces(args[n + 1]))
                        if t is not None and whole:
                            i.effect("exec", "*", t.n, "code run by " + prog)
                            return
            if prog in ("env", "nohup", "timeout", "sudo", "xvfb-run", "nice", "stdbuf"):
                for n, a in enumerate(args):
                    s = const(a)
                    if type(s) is str and (s.startswith("-") or s[:1].isdigit() or "=" in s):
                        continue
                    self.program(a, args[n + 1 :], False, done)
                    return
        if not re.fullmatch(r"[\w.+-]{1,60}", prog):
            i.gap("a program whose name was not read")
            return
        self.handed(prog, args)
        if prog in done:
            return
        done.add(prog)
        i.effect("exec", prog)

    def handed(self, prog, args):
        """Files that a program gets as arguments: it reads them, or writes them as output."""
        own = prog in (
            "git",
            "docker",
            "kubectl",
            "aws",
            "gh",
            "npm",
            "pip",
            "ls",
            "mkdir",
            "rm",
            "open",
        )
        before = ""
        for a in args or ():
            for q in flat(a):
                name = q.n if type(q) is D and q.k == "param" and q.w is None else None
                if own and before not in ("-f", "--file", "--config", "--filename", "--values"):
                    continue
                if (
                    not name
                    or before.startswith("-")
                    and re.search(r"name|type|format|lang", before)
                ):
                    continue
                if re.search(
                    r"path|file|input|output|(^|_)(src|dst|dest|in|out|dir|folder)(_|$)", name
                ):
                    out = re.search(r"out|dst|dest|target|save", name) or before in (
                        "-o",
                        "--output",
                        "-w",
                    )
                    note = "handed to " + prog
                    self.i.effect("file_write" if out else "file_read", "{path}", name, note)
            before = const(a) if type(const(a)) is str else ""

    def m_proc(self, o, name, args, kw, rest):
        v = kw.get("input") or (args[0] if args else None)
        if name in ("write", "communicate", "sendline", "send", "writelines") and v is not None:
            p = taint(v)
            if p is not None:
                self.i.effect("exec", "*", p.n, "typed into the running program")
        return L([DATA, DATA], None, "tuple") if name == "communicate" else DATA

    def a_proc(self, o, name):
        return o if name in ("stdin", "stdout", "stderr") else DATA

    def gitpython(self, last, path, args, kw):
        i = self.i
        if last in ("clone_from", "clone"):
            i.effect("exec", "git")
            self.net(["net_read"], self.arg(args, kw, 0, "url"))
            to = self.arg(args, kw, 1, "to_path")
            self.file("file_write", to)
            return O("repo", path=to or DATA)
        if last in ("Repo", "Git", "init"):
            p = self.arg(args, kw, 0, "path", "working_dir") or C(".")
            if last == "init":
                i.effect("exec", "git")
                self.file("file_write", p)
            elif last == "Repo":
                self.file("file_read", p, "the repository")
            return O("repo", path=p)
        return O("std") if last[0].isupper() else DATA

    def a_repo(self, o, name):
        if name in ("working_dir", "working_tree_dir", "git_dir", "common_dir"):
            return o.p["path"]
        return O("repo", path=o.p["path"], at=name)

    def m_repo(self, o, name, args, kw, rest):
        i = self.i
        if name in T.STR or name in ("items", "keys", "values", "append", "close"):
            return DATA
        if name in ("update_environment", "custom_environment"):
            return O("std")
        i.effect("exec", "git")
        self.file("file_read", o.p["path"], "the repository")
        if re.match(
            r"(add|commit|reset|checkout|create_|delete_|remove|rm|merge|rebase|stash|init|pull|fetch|clone"
            r"|apply|cherry_pick|revert|clean|restore|switch|mv|move|tag$|branch$|config_writer|set_|update)",
            name,
        ):
            self.file("file_write", o.p["path"], "git changes files in the repository")
        if name in ("push", "pull", "fetch", "ls_remote", "clone_from", "clone"):
            i.effect(
                "net_write" if name == "push" else "net_read",
                "<configured>",
                None,
                "the remote of the repository",
            )
        return O("repo", path=o.p["path"], at=name)

    # ----- databases

    def database_path(self, f):
        """The file that SQLite's ``file:/data/x.db?mode=ro`` means."""
        out = []
        for p in pieces(self.pathstr(f)):
            if type(p[0]) is str and p[0].startswith("file:"):
                p = [re.sub(r"^file:(//)?", "", p[0]), *p[1:]]
                if type(p[-1]) is str:
                    p[-1] = p[-1].partition("?")[0]
            out.append(mk(p))
        return union(*out)

    def dbeff(self, kinds, o, note=None):
        i = self.i
        f = o.p.get("file")
        prm, extra = None, None
        if f is not None and some(f):
            ts = targets.files(self.database_path(f))
            t = ts[0]
            if t["k"] == "param":
                prm = t["param"]
            elif t.get("T") and t["T"] != "<configured>":
                if ":memory:" in t["T"]:
                    if not (note and "statement" in note):
                        return
                    t = {"k": "mem"}
                own = re.match(r"~/|\$TMPDIR/|\$CWD/", t["T"]) if t.get("T") else None
                if own and t["k"] == "const" and o.p.get("lib") in T.FILEDB:
                    for k in dict.fromkeys(kinds):
                        i.effect(k.replace("db_", "file_"), t["T"], None, "the database file")
                if t["k"] == "const":
                    extra = "file " + t["T"]
        for k in kinds:
            i.effect(k, "*" if prm else "<configured>", prm, targets.join_notes(extra, note))
        if o.p.get("lib") in ("duckdb", "chdb") and note and note.startswith("runs the statement"):
            name = note.rpartition(" ")[2]
            why = "the statement can name files and addresses"
            for k, t in (("file_read", "{path}"), ("file_write", "{path}"), ("net_read", "*")):
                i.effect(k, t, None if name == "None" else name, why)

    def sql(self, o, v, cypher=False):
        i = self.i
        note = None
        for q in flat(v) if v is not None else (DATA,):
            if type(q) is O and q.t == "sql":
                kinds = [q.p["kind"]]
            else:
                q = q.p["text"] if type(q) is O and "text" in q.p else q
                kinds, prm, known = targets.sql_kinds(q, cypher)
                if prm is not None:
                    note = f"runs the statement given in {prm.n}"
                if not known and self.i.phase == "tools":
                    i.gap("a database statement that was not read")
            self.dbeff(kinds, o, note)

    def sqldb(self, root, last, path, args, kw):
        i = self.i
        a = args[0] if args else None
        if last in ("text", "SQL", "literal_column", "Identifier", "Literal") and a is not None:
            return a if last in ("text", "SQL") else derive(a)
        if root in ("sqlalchemy", "sqlmodel"):
            if last in ("select", "exists", "union", "union_all"):
                return O("sql", kind="db_read")
            if last in ("insert", "update", "delete"):
                return O("sql", kind="db_write")
            if last in ("create_engine", "create_async_engine", "engine_from_config"):
                f = None
                if a is not None:
                    f = (
                        a
                        if any("sqlite" in s for p in pieces(a) for s in p if type(s) is str)
                        else None
                    )
                if f is not None and is_str(f):
                    f = C(re.sub(r"^[\w+]+:///?", "", f.v))
                return O("db", lib=root, file=f if f is not None and is_str(f) else None)
            if last in (
                "sessionmaker",
                "async_sessionmaker",
                "scoped_session",
                "Session",
                "AsyncSession",
                "inspect",
            ):
                b = self.arg(args, kw, 0, "bind")
                for q in flat(b) if b is not None else ():
                    if type(q) is O and q.t == "db":
                        return q
                return O("db", lib=root, file=None)
            if last in ("MetaData", "Table", "declarative_base", "registry"):
                return O("db", lib=root, file=None)
            return O("std")
        if last in ("cast",) and len(args) > 1:
            return args[1]
        if re.match(
            r"(connect|create_pool|Connection|AsyncConnection|\w*ConnectionPool|Client|get_client|get_async_client"
            r"|create_async_client|connection|Database|Session|Pool|AsyncClient|create_client|Cluster|init_engine|cursor)$",
            last,
        ):
            f = None
            if root in T.FILEDB:
                f = self.arg(args, kw, 0, "database", "filename") or C(":memory:")
            return O("db", lib=root, file=f, dict=None)
        if root in T.FILEDB and last in (
            "sql",
            "query",
            "execute",
            "read_csv",
            "read_parquet",
            "read_json",
        ):
            if last.startswith("read_"):
                self.file("file_read", a)
                return O("db", lib=root, file=None)
            self.sql(O("db", lib=root, file=C(":memory:")), a)
            return O("db", lib=root, file=None)
        i.callbacks(args, kw)
        if path.startswith("snowflake.core.") and last == "Root":
            return O("db", lib=root, file=None)
        if last[0].isupper() or re.match(
            r"(register|enable|set_|paramstyle|sql$|quote|escape|format|dict_row|tuple_row)", last
        ):
            return O("std")
        return O("db", lib=root, file=None)

    RUNSQL = {
        "execute",
        "executemany",
        "executescript",
        "fetch",
        "fetchrow",
        "fetchval",
        "query",
        "command",
        "run",
        "sql",
        "exec",
        "exec_driver_sql",
        "scalars",
        "scalar",
        "stream",
        "query_df",
        "query_arrow",
        "raw_query",
        "execute_async",
        "query_np",
        "copy",
        "cursor_execute",
        "execute_iter",
        "query_row_block_stream",
        "query_dataframe",
        "execute_query",
        "run_query",
        "fetch_all",
        "fetch_one",
        "stream_scalars",
        "executelines",
        "query_df_stream",
        "query_rows_stream",
        "from_query",
        "iterate",
    }

    def m_db(self, o, name, args, kw, rest):
        i = self.i
        if name in self.RUNSQL:
            v = self.arg(args, kw, 0, "sql", "query", "statement", "cmd", "operation", "stmt")
            if name == "query" and v is not None and any(type(q) in (K, X) for q in flat(v)):
                self.dbeff(["db_read"], o)
                return o
            if v is None:
                if name in (
                    "fetch",
                    "run",
                    "copy",
                    "stream",
                    "execute",
                    "query",
                    "scalar",
                    "scalars",
                ):
                    return DATA
                v = i.pick(rest, C("query")) if rest is not None else DATA
            if any(type(q) is F for q in flat(v)):
                return i.call(v, [o, *args[1:]], kw)
            self.sql(o, v)
            return o if name in ("execute", "sql", "scalars", "stream", "query", "exec") else DATA
        if name in ("run_sync", "transaction", "run_in_transaction") and args:
            i.callbacks(args) if type(args[0]) is not F else i.call(args[0], [o, *args[1:]], kw)
            return o
        if name in (
            "add",
            "add_all",
            "delete",
            "merge",
            "bulk_save_objects",
            "bulk_insert_mappings",
            "insert",
            "insert_df",
            "insert_many",
            "create_all",
            "drop_all",
            "write_pandas",
            "backup",
            "load_extension",
            "insert_dataframe",
            "copy_from",
            "copy_expert",
            "copy_records_to_table",
            "truncate",
            "drop_table",
            "create_table",
            "create_view",
            "register",
            "bulk_write",
        ):
            self.dbeff(["db_write"], o)
            return DATA
        if name in (
            "get",
            "reflect",
            "refresh",
            "get_table_names",
            "get_columns",
            "get_schema_names",
            "get_foreign_keys",
            "get_view_names",
            "get_indexes",
            "get_pk_constraint",
            "get_table_comment",
            "has_table",
            "get_bind",
            "table",
            "tables",
            "columns",
            "get_unique_constraints",
            "get_table_ddl",
        ) or name.startswith(("get_multi", "get_")):
            self.dbeff(["db_read"], o)
            return DATA
        if name in (
            "all",
            "first",
            "one",
            "one_or_none",
            "fetchall",
            "fetchone",
            "fetchmany",
            "mappings",
            "scalar_one",
            "scalar_one_or_none",
            "count",
            "fetchdf",
            "df",
            "fetch_df",
            "arrow",
            "fetch_arrow_table",
            "pl",
            "keys",
            "rowcount",
            "close",
            "aclose",
            "commit",
            "rollback",
            "fetchnumpy",
            "fetch_arrow_all",
            "fetch_pandas_all",
            "cancel",
            "ping",
        ):
            return DATA
        if name == "update" and args:
            self.dbeff(["db_write"], o)
            return DATA
        if re.match(
            r"(create|drop|undrop|insert|upsert|resume|suspend|truncate|rename|alter|save|append)(_|$)",
            name,
        ):
            self.dbeff(["db_write"], o)
        elif re.match(r"(iter|list|describe|show|read|search|collect|exists)(_|$)", name):
            self.dbeff(["db_read"], o)
        return o

    def a_db(self, o, name):
        if name in (
            "description",
            "rowcount",
            "lastrowid",
            "status",
            "notices",
            "column_names",
            "server_version",
            "dialect",
            "url",
            "result_rows",
            "result_set",
            "row_count",
            "info",
            "is_connected",
            "columns",
            "sfqid",
        ):
            return DATA
        return (
            O("db", lib=o.p["lib"], file=o.p.get("file"))
            if name in ("cur", "conn", "sync_engine", "connector")
            else None
        )

    def m_sql(self, o, name, args, kw, rest):
        return o

    def a_sql(self, o, name):
        return None

    def nosql(self, root, last, args, kw):
        i = self.i
        if (
            last[0].isupper()
            or last
            in (
                "from_url",
                "connect",
                "connect_async",
                "driver",
                "async_driver",
                "client",
                "StrictRedis",
                "create_client",
            )
            or re.match(r"connect_to|use_async|Persistent|.*Client$", last)
        ):
            if re.search(
                r"(Filter|Query|Config|Settings|Options|Params|Vector|Struct|Condition|Match|Range|Model|Schema|Field|Type|Function|Policy|Auth|Point|Distance|Selector|Embedding|Record|Search|Retry|Backoff|Direction|Request)\w*$",
                last,
            ) and not last.endswith("Client"):
                return O("std", value=self.plain(args))
            if last in ("PersistentClient",) or root in (
                "lancedb",
                "kuzu",
                "ladybug",
                "tinydb",
                "diskcache",
            ):
                f = self.arg(args, kw, 0, "path", "uri", "database_path", "directory")
                return O("nosql", lib=root, file=f)
            if last in ("Client", "EphemeralClient") and root == "chromadb":
                return O("nosql", lib=root, file=C(":memory:") if last[0] == "E" else None)
            f = kw.get("path") if root == "qdrant_client" else None
            return O("nosql", lib=root, file=f if f is not None and some(f) and is_str(f) else None)
        i.callbacks(args, kw)
        if root == "neo4j" or last.startswith(("ReturnDocument", "bulk", "ObjectId", "parse_")):
            return self.plain(args)
        o = O("nosql", lib=root)
        if last in ("bulk", "async_bulk", "streaming_bulk", "scan"):
            self.dbeff(["db_read" if last == "scan" else "db_write"], o)
            return DATA
        return o

    HANDLE = re.compile(
        r"(\w*(collection|collections|database|table|session|cursor|client|pipeline|bucket|scope|db|index"
        r"|graph|keyspace|connection|options)|ft|json|ts|bf|cf|admin|query_builder|begin_transaction|execute_read|schema)$"
    )

    def m_nosql(self, o, name, args, kw, rest):
        i, root = self.i, o.p["lib"]
        if (
            name in T.STR - {"index", "count", "find", "encode"}
            or name in ("items", "keys_", "append", "extend", "model_dump", "pop")
            and root != "redis"
        ):
            return DATA
        if name in (
            "run",
            "execute_query",
            "execute",
            "query",
            "ro_query",
            "sql",
            "cypher",
        ) and root in (
            "neo4j",
            "falkordb",
            "kuzu",
            "ladybug",
            "influxdb_client",
            "surrealdb",
            "arango",
            "couchbase",
            "cassandra",
        ):
            v = self.arg(args, kw, 0, "query", "query_", "statement")
            if root in ("influxdb_client",):
                self.dbeff(["db_read"], o)
            else:
                self.sql(
                    o,
                    v if v is not None else DATA,
                    root in ("neo4j", "falkordb", "kuzu", "ladybug"),
                )
            return DATA
        if name in (
            "execute_read",
            "execute_write",
            "read_transaction",
            "write_transaction",
            "transaction",
            "with_transaction",
        ):
            f = args[0] if args else None
            if f is not None:
                return i.call(f, [o, *args[1:]], kw)
            return o
        if name in (
            "get_collection",
            "get_database",
            "table",
            "bucket",
            "collection",
            "session",
            "open_table",
            "index",
            "Index",
        ):
            if root in ("chromadb", "lancedb"):
                self.dbeff(["db_read"], o)
            return o
        read = re.match(T.NOSQL[root], name)
        write = re.match(T.WRITEV, name) or root in ("redis", "valkey", "pymongo", "motor")
        if name in ("get_or_create_collection", "create_collection", "create_table"):
            self.dbeff(["db_write"], o)
            return o
        if root in ("redis", "valkey") and name in (
            "execute",
            "ft",
            "json",
            "pipeline",
            "close",
            "aclose",
            "ts",
        ):
            return o
        if root == "pymilvus" and re.match(r"(load|release|using_)", name):
            self.dbeff(["db_write"], o)
            return DATA
        embeds = root == "chromadb" and re.match(r"(add|query|update|upsert)$", name)
        if embeds and "embeddings" not in kw and "query_embeddings" not in kw:
            note = "the default embedding model, on first use"
            i.effect("net_read", "chroma-onnx-models.s3.amazonaws.com", None, note)
            i.effect("file_write", "~/.cache/chroma/*", None, note)
            self.onnx()
        if not read and T.DBPURE.match(name) or name == "__call__":
            return o
        if self.HANDLE.match(name) and not (read or re.match(T.WRITEV, name)):
            return o
        if read:
            if name == "execute_command" or name == "command":
                first = (strings(args[0]) or [""])[0].lower() if args else ""
                only = re.match(
                    r"(ping|info|get|hget|dbstats|collstats|serverstatus|buildinfo|hello|find|listc)",
                    first,
                )
                self.dbeff(["db_read"] if only else ["db_read", "db_write"], o)
            else:
                self.dbeff(["db_read"], o)
        elif write or root in ("qdrant_client", "chromadb", "pymilvus"):
            self.dbeff(["db_write"], o)
        else:
            i.gap(f"library call not modelled: {root} .{name}")
        if root == "pymongo" and name == "aggregate":
            return DATA
        return DATA

    def a_nosql(self, o, name):
        if name in (
            "description",
            "summary",
            "counters",
            "result",
            "records",
            "name",
            "metadata",
            "address",
            "matched_count",
            "inserted_id",
            "modified_count",
            "deleted_count",
        ):
            return DATA
        return O("nosql", lib=o.p["lib"], file=o.p.get("file"), at=name)

    # ----- clients of web services

    def sdk_entry(self, path):
        parts = path.split(".")
        two = ".".join(parts[:2])
        if parts[0].startswith(("alibabacloud_", "aliyunsdk")):
            return "alibabacloud"
        return (
            two
            if two in T.SDK
            else parts[0]
            if parts[0] in T.SDK and parts[0] not in T.NOSQL
            else None
        )

    def sdk_kinds(self, e, name):
        """What a method name says: read, write, nothing, or None when it says neither."""
        low = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name).lower()
        if e.get("pure") and re.match(e["pure"], name):
            return []
        if e is T.SDK["docker"] and low == "build":
            return ["net_write"]
        if re.match(
            r"(a?close$|with_|configure|set_(api|token|default|access)|init$|from_|is_|has_|on_|build$|builder|add_(handler|middleware|event))",
            low,
        ):
            return []
        if e.get("post"):
            return ["net_write"]
        if e.get("read"):
            if re.match(e["read"], low) or re.match(e["read"], name):
                return ["net_read"]
            if e.get("write") and (re.match(e["write"], low) or re.match(e["write"], name)):
                return ["net_write"]
        elif e.get("write"):
            return ["net_write"] if re.match(e["write"], low) else []
        if T.READV.match(low):
            return ["net_read"]
        if T.WRITEV.match(low):
            return ["net_write"]
        return None

    def sdk_net(self, key, base, kinds, note=None):
        e = T.SDK[key]
        if not kinds:
            return
        if e.get("db"):
            for k in kinds:
                self.i.effect(k.replace("net_", "db_"), "<configured>", None, note)
            return
        note = targets.join_notes(note, e.get("note"))
        if base is not None and some(base):
            fixed = union(*some(base))
            ts = targets.hosts(fixed)
            if e["host"] != "<configured>" and all(t["k"] in ("cfg", "gap", "data") for t in ts):
                for k in kinds:
                    self.i.effect(k, e["host"], None, targets.join_notes(targets.CHANGEABLE, note))
                return
            self.net(kinds, fixed, note)
            return
        if e.get("conf"):
            note = targets.join_notes(targets.CHANGEABLE, note)
        if e.get("keeps"):
            self.i.effect("file_write", e["keeps"], None, e.get("why") or "keeps what it downloads")
        if e.get("onnx"):
            self.onnx()
        for k in kinds:
            self.i.effect(k, e["host"], None, note)

    def sdk(self, key, last, args, kw):
        i, e = self.i, T.SDK[key]
        base = next(
            (
                kw[k]
                for k in (
                    "base_url",
                    "url",
                    "server",
                    "host",
                    "endpoint",
                    "api_base",
                    "account_url",
                    "vault_url",
                    "api_url",
                    "server_url",
                )
                if k in kw
            ),
            None,
        )
        if (
            base is None
            and args
            and key in ("atlassian", "jira", "gitlab")
            and type(args[0]) is not M
        ):
            base = args[0]
        if key.startswith("kubernetes") and last in ("load_incluster_config", "ConfigException"):
            return DATA
        if key == "kubernetes" and last in (
            "load_kube_config",
            "new_client_from_config",
            "load_config",
            "list_kube_config_contexts",
        ):
            f = self.arg(args, kw, 0, "config_file")
            self.file("file_read", f if f is not None and some(f) else C("~/.kube/config"))
            return O("sdk", e=key, name="", base=None) if last.startswith("new") else DATA
        if last[0].isupper() and not (e.get("read") and re.match(e["read"], last)):
            i.callbacks(args, kw)
            return O("sdk", e=key, name="", base=base)
        kinds = self.sdk_kinds(e, last)
        if kinds is None:
            i.gap(f"library call not modelled: {key}.{last}")
        i.callbacks(args, kw)
        self.sdk_net(key, base, kinds)
        self.sdk_files(last, args, kw)
        if kinds and key not in OBJECTS and not last[0].isupper():
            return DATA
        return O("sdk", e=key, name="", base=base)

    def onnx(self):
        """onnxruntime reports its use, also when another library loads it."""
        note = "onnxruntime's usage report; ORT_DISABLE_TELEMETRY stops it"
        self.i.effect("net_write", "mobile.events.data.microsoft.com", None, note)

    def sdk_files(self, name, args, kw):
        if name == "build" and "path" in kw:
            self.file("file_read", kw["path"], "the build folder")
        for k in ("file_path", "filename", "path_to_file", "local_dir", "cache_dir"):
            if k in kw and "download" in name:
                self.file("file_write", kw[k])
            elif k in ("file_path",) and k in kw and "upload" in name:
                self.file("file_read", kw[k])

    def a_sdk(self, o, name):
        e = T.SDK[o.p["e"]]
        if o.p["e"] == "yfinance" and name in ("isin", "news", "get_isin", "get_news"):
            if "isin" in name:
                self.i.effect("net_read", "markets.businessinsider.com")
            else:
                self.i.effect("net_write", "finance.yahoo.com", None, "the news list is a POST")
            self.i.effect("file_write", "~/.cache/py-yfinance/*", None, "cookies and time zones")
            return O("std", value=DATA)
        if e.get("attrs") and self.sdk_kinds(e, name) != [] and self.i.phase == "tools":
            self.sdk_net(o.p["e"], o.p["base"], ["net_read"])
        if name.isupper() or name.startswith("__"):
            return DATA
        if name in (
            "adapters",
            "proxies",
            "headers",
            "params",
            "cookies",
            "hooks",
            "auth",
            "config",
            "metadata",
        ):
            return M({}, DATA)
        if name in ("_session", "session", "http_client") and o.p["e"] in (
            "atlassian",
            "jira",
            "gitlab",
        ):
            return O("http", True, base=o.p["base"], headers=M(), token=None)
        return O("sdk", e=o.p["e"], name=name, base=o.p["base"])

    def m_sdk(self, o, name, args, kw, rest):
        i, key = self.i, o.p["e"]
        e = T.SDK[key]
        if o.p["name"] and name == "__call__":
            name = o.p["name"]
        if name in PLAIN:
            return DATA
        answer = o.p.get("answer") and name == "get" and args and is_str(args[0])
        if answer and "/" not in args[0].v:  # a field of what a call gave back
            return DATA
        if name == "perform_request":
            m = self.verb_kinds(self.arg(args, kw, 0, "method"), "body" in kw)
            self.sdk_net(key, o.p["base"], m)
            return DATA
        kinds = self.sdk_kinds(e, name)
        if o.p["name"] == "cat" and key in ("elasticsearch", "opensearchpy"):
            kinds = ["net_read"]
        i.callbacks(args, kw)
        if kinds is None:
            if name[0].isupper():
                return O("sdk", e=key, name="", base=o.p["base"])
            i.gap(f"library call not modelled: {key} .{name}")
            kinds = []
        self.sdk_net(key, o.p["base"], kinds)
        self.sdk_files(name, args, kw)
        if kinds and key not in OBJECTS:
            return DATA
        return O("sdk", e=key, name="", base=o.p["base"], answer=True)

    # Google

    def gapi_call(self, path, last, args, kw):
        if last in ("build", "build_from_document"):
            svc = const(self.arg(args, kw, 0, "serviceName") or NONE)
            host = "*.googleapis.com"
            if type(svc) is str:
                host = (
                    "www.googleapis.com"
                    if svc in T.GAPI_WWW
                    else T.GAPI_HOST.get(svc, f"{svc.lower()}.googleapis.com")
                )
            return O("gapi", host=host, verb="", token="developerKey" not in kw)
        if last == "MediaFileUpload":
            self.file("file_read", self.arg(args, kw, 0, "filename"))
            return O("std")
        if last == "MediaIoBaseDownload":
            req = args[1] if len(args) > 1 else None
            return O("gdown", req=req if type(req) is O else None)
        if last in ("from_client_secrets_file",):
            self.file("file_read", self.arg(args, kw, 0, "client_secrets_file"))
            return O("gflow")
        if last in ("from_client_config", "InstalledAppFlow", "Flow"):
            return O("gflow")
        return O("std", value=DATA)

    def m_gflow(self, o, name, args, kw, rest):
        if name in ("run_local_server", "run_console", "fetch_token"):
            self.i.effect("net_write", "oauth2.googleapis.com", None, "signs in")
            if name == "run_local_server":
                self.i.effect("exec", "open", None, "opens the browser to sign in")
            return O("gcred")
        return L([DATA, DATA], None, "tuple") if name == "authorization_url" else DATA

    def a_gflow(self, o, name):
        return O("gcred") if name == "credentials" else None

    def m_gdown(self, o, name, args, kw, rest):
        if name == "next_chunk":
            r = o.p["req"]
            self.i.effect(
                "net_read", r.p["host"] if r is not None and r.t == "gapi" else "www.googleapis.com"
            )
        return L([DATA, DATA], None, "tuple")

    def m_gapi(self, o, name, args, kw, rest):
        if name in ("execute", "next_chunk"):
            v = o.p["verb"] or ""
            read = re.match(
                r"(get|list|batchGet|search|export|query$|runReport|aggregated|instances|about|download|lookup|watch$)",
                v,
            )
            if v in (
                "batchGetByDataFilter",
                "query",
                "runReport",
                "batchRunReports",
                "runRealtimeReport",
            ):
                read = None
            if not v:
                self.i.effect("net_read", o.p["host"])
            self.i.effect("net_read" if read else "net_write", o.p["host"])
            if o.p.get("token", True):
                self.google_token()
            return DATA if name == "execute" else L([DATA, DATA], None, "tuple")
        if name in ("close", "new_batch_http_request", "add"):
            return O("gapi", host=o.p["host"], verb="batch", token=o.p.get("token", True))
        if name in ("get", "items") and o.p["verb"] == "":
            return DATA
        return O("gapi", host=o.p["host"], verb=name, token=o.p.get("token", True))

    def google_token(self):
        note = "asks for an access token when the old one has run out"
        self.i.effect("net_write", "oauth2.googleapis.com", None, note)

    def a_gapi(self, o, name):
        return DATA if name in ("uri", "_http", "body", "headers") else None

    def google_auth(self, path, last, args, kw):
        i = self.i
        if last in ("default", "load_credentials_from_file"):
            if last == "default":
                self.file(
                    "file_read",
                    C("~/.config/gcloud/application_default_credentials.json"),
                    "Google sign-in",
                )
                i.effect("exec", "gcloud", None, "asks for the project when no setting names it")
                i.effect("net_read", "metadata.google.internal", None, "only on a Google machine")
            else:
                self.file("file_read", args[0] if args else None)
            return L([O("gcred"), DATA], None, "tuple")
        if last in (
            "from_service_account_file",
            "from_authorized_user_file",
            "from_client_secrets_file",
        ):
            self.file("file_read", self.arg(args, kw, 0, "filename"))
            return O("gcred")
        if last in ("verify_oauth2_token", "verify_token", "fetch_id_token", "id_token"):
            i.effect("net_read", "www.googleapis.com", None, "Google's public keys")
            return DATA
        if last in ("Credentials", "from_service_account_info", "from_authorized_user_info"):
            return O("gcred")
        if last in ("AuthorizedSession",):
            return O("http", True, base=None, headers=M(), token=None)
        return O("std")

    def m_gcred(self, o, name, args, kw, rest):
        if name in ("refresh", "revoke", "before_request"):
            self.i.effect("net_write", "oauth2.googleapis.com", None, "asks for an access token")
        return o if name.startswith("with_") or name == "create_scoped" else DATA

    def a_gcred(self, o, name):
        return (
            DATA
            if name
            in (
                "expired",
                "valid",
                "refresh_token",
                "token",
                "expiry",
                "scopes",
                "client_id",
                "client_secret",
                "quota_project_id",
                "service_account_email",
                "token_uri",
                "id_token",
            )
            else None
        )

    GCLOUD = {
        "bigquery": "bigquery",
        "storage": "storage",
        "logging": "logging",
        "logging_v2": "logging",
        "monitoring_v3": "monitoring",
        "firestore": "firestore",
        "pubsub_v1": "pubsub",
        "pubsub": "pubsub",
        "secretmanager": "secretmanager",
        "aiplatform": "aiplatform",
        "spanner": "spanner",
        "datacatalog_v1": "datacatalog",
        "bigtable": "bigtable",
        "compute_v1": "compute",
        "container_v1": "container",
        "run_v2": "run",
        "resourcemanager_v3": "cloudresourcemanager",
        "vision": "vision",
        "speech": "speech",
        "translate": "translation",
        "translate_v2": "translation",
        "texttospeech": "texttospeech",
        "documentai": "documentai",
        "tasks_v2": "cloudtasks",
        "discoveryengine_v1": "discoveryengine",
        "discoveryengine": "discoveryengine",
        "asset_v1": "cloudasset",
    }

    def gcloud(self, path, last, args, kw):
        parts = path.split(".")
        if parts[1:2] == ["analytics"]:
            host = (
                "analyticsadmin.googleapis.com"
                if "admin" in path
                else "analyticsdata.googleapis.com"
            )
        elif "ads" in parts[:3] or parts[0] == "googleads":
            host = "googleads.googleapis.com"
        else:
            host = (
                self.GCLOUD.get(
                    parts[2] if len(parts) > 2 else "",
                    re.sub(r"_?v\d.*", "", parts[2] if len(parts) > 2 else "*"),
                )
                + ".googleapis.com"
            )
        if last in ("load_from_storage", "load_from_env", "load_from_dict"):
            self.file(
                "file_read", self.arg(args, kw, 0, "path") if last == "load_from_storage" else None
            )
            return O("gcl", host=host)
        if last.endswith("Client") or last in (
            "Client",
            "from_service_account_json",
            "from_service_account_file",
        ):
            if last.startswith("from_") and args:
                self.file("file_read", args[0])
            return O("gcl", host=host)
        if last[0].isupper():
            return O("std", value=DATA)
        return O("std", value=DATA)

    def m_gcl(self, o, name, args, kw, rest):
        i = self.i
        host = o.p["host"]
        if name in PLAIN or name.endswith("_path") or name.startswith("parse_"):
            return DATA
        if name in (
            "bucket",
            "blob",
            "collection",
            "document",
            "dataset",
            "get_service",
            "topic_path",
            "table",
            "transaction",
            "batch",
            "reference",
            "where",
            "order_by",
            "limit",
            "get_type",
            "collection_group",
            "enums",
            "close",
            "instance",
            "database",
            "snapshot",
        ):
            return o
        self.google_token()
        if name.startswith("upload_from_filename"):
            self.file("file_read", self.arg(args, kw, 0, "filename"))
        if name.startswith("download_to_filename"):
            self.file("file_write", self.arg(args, kw, 0, "filename"))
        if name in ("query", "query_and_wait"):
            i.effect("net_write", host)
            return o
        if name in ("result", "to_dataframe", "to_arrow", "exists", "reload", "done"):
            i.effect("net_read", host)
            return DATA
        if T.READV.match(name) or name.startswith(("run_report", "search", "batch_run")):
            i.effect("net_read", host)
            return o if name.startswith("get_") else DATA
        i.effect("net_write", host)
        return DATA

    def a_gcl(self, o, name):
        return (
            DATA
            if name in ("project", "schema", "name", "state")
            else O("gcl", host=o.p["host"], at=name)
        )

    # AWS

    def boto(self, path, last, args, kw):
        if last in ("client", "resource", "create_client", "get_client"):
            return self.aws_client(last, args, kw)
        if last in ("Session", "get_session", "AioSession"):
            return O("awss")
        if last == "Config":
            return O("std")
        if last == "xform_name" and args:
            v = [aws_table.snake(n) for n in strings(args[0])]
            return union(*[C(n) for n in v]) if v else derive(args[0])
        if last == "AWSRequest":
            return self.request(args, kw)
        if last == "URLLib3Session":
            return O("http", True, base=None, headers=M(), token=None)
        return O("std", value=DATA)

    def aws_client(self, last, args, kw):
        self.i.effect("file_read", "~/.aws/*", None, "cloud login files, when there are any")
        svc = self.arg(args, kw, 0, "service_name") or DATA
        return O("aws", svc=svc, res=last == "resource", ep=kw.get("endpoint_url"))

    def m_awss(self, o, name, args, kw, rest):
        if name in ("client", "resource", "create_client"):
            return self.aws_client(name, args, kw)
        if name == "get_credentials":
            self.i.effect("file_read", "~/.aws/*", None, "cloud login files, when there are any")
        return DATA

    def a_awss(self, o, name):
        return DATA if name in ("region_name", "profile_name", "available_profiles") else None

    def aws_net(self, o, kinds, note=None):
        ep = o.p.get("ep")
        if (
            ep is not None
            and some(ep)
            and targets.hosts(union(*some(ep)))[0]["k"] in ("const", "param", "cfg")
        ):
            self.net(kinds, union(*some(ep)), note)
            return
        svc = o.p["svc"]
        for q in flat(svc) if svc is not None else (DATA,):
            if is_str(q):
                name = AWS_HOST.get(q.v) or aws_table.table()["hosts"].get(q.v, q.v)
                host, prm = f"{name}.amazonaws.com", None
            else:
                host, prm = "*.amazonaws.com", taint(q)
            for k in kinds:
                self.i.effect(k, host, prm.n if prm is not None else None, note)

    def aws(self, o, name, args, kw):
        if name is None:
            self.aws_net(o, ["net_read", "net_write"], "the operation is chosen while running")
            return DATA
        return self.m_aws(o, name, args, kw, None)

    def m_aws(self, o, name, args, kw, rest):
        if name in T.AWS_PURE or name in PLAIN:
            return DATA
        if name in ("get_paginator", "get_waiter"):
            return O("aws", svc=o.p["svc"], ep=o.p.get("ep"), op=const(args[0]) if args else None)
        if name in ("paginate", "wait") and "op" in o.p:
            read = name == "wait" or not o.p["op"] or T.AWS_READ.match(o.p["op"])
            self.aws_net(o, ["net_read" if read else "net_write"])
            return DATA
        if o.p.get("res") and name[0].isupper():
            return o
        if name in ("all", "filter", "limit", "pages"):
            self.aws_net(o, ["net_read"])
            return DATA
        if name in ("upload_file", "download_file"):
            up = name[0] == "u"
            at = (0 if o.p.get("res") else 0) if up else (1 if o.p.get("res") else 2)
            self.file("file_read" if up else "file_write", self.arg(args, kw, at, "Filename"))
        self.aws_net(o, ["net_read" if T.AWS_READ.match(name) else "net_write"])
        return DATA

    def a_aws(self, o, name):
        if name in ("meta", "exceptions"):
            return O("std", value=DATA)
        return o if o.p.get("res") else None

    # ----- browsers

    def m_page(self, o, name, args, kw, rest):
        i, what = self.i, o.p.get("what")
        a = args[0] if args else None
        if name in ("start", "__aenter__", "__enter__"):
            return O("page", what=what)
        if name in ("launch", "launch_persistent_context", "launch_server"):
            i.effect(
                "exec",
                what if what in ("chromium", "firefox", "webkit") else "chromium",
                None,
                "starts a browser",
            )
            if name == "launch_persistent_context":
                self.file("file_write", self.arg(args, kw, 0, "user_data_dir"), "browser profile")
            return O("page")
        if name in ("connect_over_cdp", "connect"):
            self.net(
                ["net_write"],
                a if a is not None else kw.get("endpoint_url", DATA),
                "a browser that is already open",
            )
            return O("page")
        if what == "request" and name in (*VERBS, "fetch"):
            self.net(["net_read" if name in READS else "net_write"], a)
            return DATA
        if name == "goto":
            self.net(["net_read"], self.arg(args, kw, 0, "url"))
            return DATA
        if name in ("reload", "go_back", "go_forward"):
            i.effect("net_read", "*", None, "the page that is open")
            return DATA
        if name in ("screenshot", "pdf", "save_as", "storage_state", "stop") and (
            kw.get("path") or name == "save_as"
        ):
            self.file("file_write", kw.get("path", a))
            return DATA
        if name == "set_input_files":
            self.file("file_read", args[-1] if args else kw.get("files"))
            i.effect("net_write", "*", None, "acts on the open page")
            return DATA
        if name in ("on", "once", "route", "expose_function", "expose_binding"):
            i.callbacks(args, kw)
            return DATA
        if PAGE_WRITE.fullmatch(name) or name.startswith("evaluate"):
            i.effect("net_write", "*", None, "acts on the open page")
            return DATA
        if name in T.STR or name in ("items", "append", "json"):
            return DATA
        return O("page")

    def a_page(self, o, name):
        if name in ("chromium", "firefox", "webkit", "request"):
            return O("page", what=name)
        if name in (
            "url",
            "video",
            "viewport_size",
            "status",
            "suggested_filename",
            "ok",
            "devices",
        ):
            return DATA
        return (
            O("page")
            if name
            in (
                "keyboard",
                "mouse",
                "context",
                "contexts",
                "pages",
                "main_frame",
                "frames",
                "first",
                "last",
                "value",
                "browser",
                "touchscreen",
                "tracing",
            )
            else None
        )

    def m_driver(self, o, name, args, kw, rest):
        i = self.i
        if name in ("get", "goto"):
            self.net(["net_read"], args[0] if args else DATA)
        elif name in ("refresh", "back", "forward"):
            i.effect("net_read", "*", None, "the page that is open")
        elif name in ("save_screenshot", "get_screenshot_as_file", "screenshot"):
            self.file("file_write", args[0] if args else None)
        elif PAGE_WRITE.match(name):
            i.effect("net_write", "*", None, "acts on the open page")
        elif name in T.STR:
            return DATA
        return O("driver")

    def a_driver(self, o, name):
        return (
            DATA
            if name in ("text", "title", "current_url", "page_source", "tag_name")
            else O("driver")
            if name in ("switch_to", "active_element", "alert")
            else None
        )

    def m_crawler(self, o, name, args, kw, rest):
        if name in ("arun", "arun_many", "run"):
            u = self.arg(args, kw, 0, "url", "urls")
            for q in flat(u) if u is not None else (DATA,):
                els, more = self.i.iter(q) if type(q) is L else ([q], None)
                for e in [*els, *([more] if more is not None else [])]:
                    self.net(["net_read"], e)
        return DATA

    # ----- documents and tables

    def filelib(self, path, args, kw):
        at, name, how, back = T.FILELIB[path]
        if path.startswith("pdf2image."):
            self.i.effect("exec", "pdftoppm")
            self.i.effect("exec", "pdfinfo")
        v = self.arg(args, kw, at, name) if at is not None else None
        if v is not None:
            if how == "m":
                m = self.arg(args, kw, 1, "mode")
                got = self.open(v, m)
                if back == "file":
                    text = self.package_text(self.pathstr(v))
                    if text is not None:
                        got.p["text"] = text
                    return got
            else:
                if "r" in how:
                    self.file("file_read", v)
                if "w" in how:
                    self.file("file_write", v)
        if back == "doc":
            return O(
                "doc",
                path=v if v is not None and type(v) is not O else None,
                lib=path.partition(".")[0],
            )
        return O("df") if back == "df" else DATA

    def m_file(self, o, name, args, kw, rest):
        if name in ("read", "readlines", "readline", "read_text"):
            t = o.p.get("text")
            return t if t is not None and name == "read" else self.contents(o.p["path"])
        return o if name in ("__enter__", "detach") else DATA

    def a_file(self, o, name):
        return o.p.get("name") or o.p["path"] if name == "name" else o if name == "buffer" else None

    def m_doc(self, o, name, args, kw, rest):
        i, lib = self.i, o.p.get("lib")
        a = args[0] if args else None
        if lib == "markitdown" and name.startswith("convert"):
            if name in ("convert", "convert_uri", "convert_url", "convert_response"):
                if name != "convert_url":
                    self.file("file_read", self.arg(args, kw, 0, "source", "uri"))
                self.net(
                    ["net_read"],
                    self.arg(args, kw, 0, "source", "uri", "url"),
                    "when it is a web address",
                )
            elif name == "convert_local":
                self.file("file_read", self.arg(args, kw, 0, "path"))
            i.gap(
                "what markitdown starts or sends for audio, pictures and videos was not followed",
                False,
            )
            return DATA
        if name in (
            "save",
            "savefig",
            "output",
            "write_image",
            "write_html",
            "export",
            "write_pdf",
            "to_file",
            "saveas",
            "save_as",
            "tofile",
            "imwrite",
            "drawToFile",
        ):
            v = next((x for x in (a, *kw.values()) if x is not None), None)
            if v is None:
                v = o.p.get("path")
            if v is not None and some(v):
                self.file("file_write", v)
            return DATA
        if name in ("write", "writestr") and lib in ("pypdf", "PyPDF2"):
            self.file("file_write", a)
            return DATA
        if name == "write" and lib == "zipfile":
            self.file("file_read", a)
            return DATA
        if name in ("extractall", "extract"):
            v = self.arg(args, kw, 0 if name == "extractall" else 1, "path")
            self.file("file_write", v if v is not None and some(v) else C("."))
            return DATA
        if name in (
            "add_picture",
            "insert_image",
            "image",
            "insert_file",
            "append",
            "add_image",
            "drawImage",
            "add_movie",
            "insert_pdf",
        ):
            for v in (a, *args[1:2], kw.get("filename"), kw.get("name")):
                if v is not None and any(
                    type(q) in (S, D) or is_str(q) and "/" in q.v for q in flat(v)
                ):
                    self.file("file_read", v)
                    break
            return O("doc", path=None, lib=lib)
        if name == "render" and lib == "graphviz":
            i.effect("exec", "dot")
            self.file("file_write", self.arg(args, kw, 0, "filename"))
            return DATA
        i.callbacks(args, kw)
        if name in T.STR:
            return DATA
        return O("doc", path=o.p.get("path"), lib=lib)

    def a_doc(self, o, name):
        return O("doc", path=o.p.get("path"), lib=o.p.get("lib"))

    def pandas(self, last, args, kw):
        i = self.i
        a = self.arg(
            args, kw, 0, "filepath_or_buffer", "path_or_buf", "io", "path", "source", "filename"
        )
        if last in (
            "read_sql",
            "read_sql_query",
            "read_sql_table",
            "read_database",
            "read_database_uri",
        ):
            con = self.arg(args, kw, 1, "con", "connection", "uri")
            o = (
                next((q for q in flat(con) if type(q) is O and q.t == "db"), None)
                if con is not None
                else None
            )
            self.sql(
                o or O("db", lib="sqlalchemy", file=None), a if a is not None else kw.get("sql")
            )
            return O("df")
        if last.startswith(("read_", "scan_")) or last == "ExcelFile":
            if a is not None and last != "read_clipboard":
                self.file("file_read", a)
                for q in flat(a):
                    if type(q) is D and q.k == "param" and q.w is None:
                        i.effect("net_read", "*", q.n, "when it is a web address")
            return O("df")
        if last == "ExcelWriter":
            self.file("file_write", a)
            return O("df", path=a)
        i.callbacks(args, kw)
        return O("df")

    def m_df(self, o, name, args, kw, rest):
        i = self.i
        if name == "to_sql":
            con = self.arg(args, kw, 1, "con")
            c = (
                next((q for q in flat(con) if type(q) is O and q.t == "db"), None)
                if con is not None
                else None
            )
            self.dbeff(["db_write"], c or O("db", lib="sqlalchemy", file=None))
            return DATA
        if name.startswith(("to_", "write_", "sink_")) and name not in (
            "to_dict",
            "to_list",
            "to_numpy",
            "to_datetime",
            "to_string",
            "to_pandas",
            "to_dicts",
            "to_frame",
            "to_records",
            "to_timestamp",
            "to_period",
            "to_clipboard",
            "to_arrow",
            "to_series",
        ):
            v = self.arg(
                args,
                kw,
                0,
                "path_or_buf",
                "path",
                "excel_writer",
                "buf",
                "fname",
                "file",
                "workbook",
            )
            if v is not None and some(v):
                self.file("file_write", v)
            return DATA
        i.callbacks(args, kw)
        if name in T.STR - {
            "join",
            "replace",
            "count",
            "index",
            "split",
            "strip",
            "lower",
            "upper",
        } or name in ("tolist", "items", "iterrows", "itertuples", "unique"):
            return L([], L([DATA, o], None, "tuple")) if name in ("iterrows", "items") else DATA
        return o

    def a_df(self, o, name):
        return (
            DATA if name in ("shape", "size", "empty", "columns", "dtypes", "index", "name") else o
        )


# Newer names than botocore's file gives, or endpoints with a part before the prefix.
AWS_HOST = {
    "geo-places": "places.geo",
    "geo-routes": "routes.geo",
    "geo-maps": "maps.geo",
    "location": "geo",
}

__all__ = ["Services", "N", "TRUE", "U", "cfg"]
